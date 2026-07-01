"""Thin Google Calendar client used by the agent's calendar tools.

Auth model: a long-lived OAuth refresh token for the calendar owner's account
(generated once via `python scripts/google_oauth_setup.py`). This is the standard
pattern for a single-owner bot on a personal Google account — the bot acts as the
owner. Secrets come from Settings; nothing is hard-coded.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from .config import Settings, get_settings

SCOPES = ["https://www.googleapis.com/auth/calendar"]
TOKEN_URI = "https://oauth2.googleapis.com/token"


class CalendarError(RuntimeError):
    pass


def _service(s: Settings):
    if not s.calendar_configured:
        raise CalendarError("Google Calendar is not configured.")
    creds = Credentials(
        token=None,
        refresh_token=s.google_refresh_token,
        client_id=s.google_client_id,
        client_secret=s.google_client_secret,
        token_uri=TOKEN_URI,
        scopes=SCOPES,
    )
    return build("calendar", "v3", credentials=creds, cache_discovery=False)


def suggest_slots(
    s: Settings | None = None,
    *,
    days_ahead: int | None = None,
    max_slots: int = 6,
) -> list[dict]:
    """Return up to `max_slots` open meeting slots within the owner's working hours.

    Each slot: {"start": iso8601, "end": iso8601, "label": "Mon 7 Jul, 14:00–14:30 BST"}.
    """
    s = s or get_settings()
    tz = ZoneInfo(s.owner_timezone)
    now = datetime.now(tz)
    duration = timedelta(minutes=s.booking_duration_minutes)
    horizon_days = days_ahead or s.booking_lookahead_days

    window_start = now + timedelta(minutes=30)
    window_end = now + timedelta(days=horizon_days)

    service = _service(s)
    busy_resp = (
        service.freebusy()
        .query(
            body={
                "timeMin": window_start.isoformat(),
                "timeMax": window_end.isoformat(),
                "timeZone": s.owner_timezone,
                "items": [{"id": s.google_calendar_id}],
            }
        )
        .execute()
    )
    busy = busy_resp["calendars"][s.google_calendar_id].get("busy", [])
    busy_intervals = [
        (datetime.fromisoformat(b["start"]), datetime.fromisoformat(b["end"])) for b in busy
    ]

    def is_free(start: datetime, end: datetime) -> bool:
        return all(end <= bs or start >= be for bs, be in busy_intervals)

    slots: list[dict] = []
    day = now.date()
    for _ in range(horizon_days + 1):
        if day.weekday() >= 5:  # skip weekends
            day += timedelta(days=1)
            continue
        cursor = datetime.combine(day, datetime.min.time(), tzinfo=tz).replace(
            hour=s.booking_workday_start_hour
        )
        day_end = cursor.replace(hour=s.booking_workday_end_hour)
        while cursor + duration <= day_end:
            slot_end = cursor + duration
            if cursor >= window_start and is_free(cursor, slot_end):
                slots.append(
                    {
                        "start": cursor.isoformat(),
                        "end": slot_end.isoformat(),
                        "label": _label(cursor, slot_end),
                    }
                )
                if len(slots) >= max_slots:
                    return slots
            cursor += duration
        day += timedelta(days=1)
    return slots


def _label(start: datetime, end: datetime) -> str:
    tzname = start.tzname() or ""
    return f"{start:%a %-d %b}, {start:%H:%M}–{end:%H:%M} {tzname}".strip()


def is_slot_available(start_iso: str, s: Settings | None = None) -> tuple[bool, str]:
    """Validate that `start_iso` is a genuine, open booking slot.

    Guards against a caller/model inventing arbitrary times: the slot must be in the
    future, within the lookahead window, on a weekday, inside working hours, aligned
    to the duration grid, and currently free. Returns (ok, human_reason).
    """
    s = s or get_settings()
    tz = ZoneInfo(s.owner_timezone)
    try:
        start = datetime.fromisoformat(start_iso)
    except ValueError:
        return False, "I couldn't read that time"
    if start.tzinfo is None:
        start = start.replace(tzinfo=tz)
    start = start.astimezone(tz)
    now = datetime.now(tz)
    duration = timedelta(minutes=s.booking_duration_minutes)
    end = start + duration

    if start < now + timedelta(minutes=5):
        return False, "it's in the past"
    if start > now + timedelta(days=s.booking_lookahead_days):
        return False, "it's beyond the booking window"
    if start.weekday() >= 5:
        return False, "meetings are weekdays only"

    work_start = start.replace(
        hour=s.booking_workday_start_hour, minute=0, second=0, microsecond=0
    )
    work_end = start.replace(hour=s.booking_workday_end_hour, minute=0, second=0, microsecond=0)
    if start < work_start or end > work_end:
        return False, "it's outside working hours"

    offset_min = (start - work_start).total_seconds() / 60
    if offset_min % s.booking_duration_minutes != 0:
        return False, "please pick one of the offered slots"

    busy = (
        _service(s)
        .freebusy()
        .query(
            body={
                "timeMin": start.isoformat(),
                "timeMax": end.isoformat(),
                "timeZone": s.owner_timezone,
                "items": [{"id": s.google_calendar_id}],
            }
        )
        .execute()["calendars"][s.google_calendar_id]
        .get("busy", [])
    )
    if busy:
        return False, "that slot was just taken"
    return True, ""


def book_meeting(
    *,
    start_iso: str,
    recruiter_name: str,
    recruiter_email: str,
    summary: str | None = None,
    notes: str | None = None,
    s: Settings | None = None,
) -> dict:
    """Create a calendar event and invite the recruiter. Returns event details."""
    s = s or get_settings()
    tz = ZoneInfo(s.owner_timezone)
    start = datetime.fromisoformat(start_iso)
    if start.tzinfo is None:
        start = start.replace(tzinfo=tz)
    end = start + timedelta(minutes=s.booking_duration_minutes)

    title = summary or f"{s.owner_name} ↔ {recruiter_name}"
    description = notes or f"Intro call booked via {s.owner_name}'s profile assistant."

    event_body = {
        "summary": title,
        "description": description,
        "start": {"dateTime": start.isoformat(), "timeZone": s.owner_timezone},
        "end": {"dateTime": end.isoformat(), "timeZone": s.owner_timezone},
        "attendees": [
            {"email": recruiter_email, "displayName": recruiter_name},
            {"email": s.owner_email, "displayName": s.owner_name},
        ],
        "reminders": {"useDefault": True},
        "conferenceData": {
            "createRequest": {
                "requestId": f"tpb-{int(start.timestamp())}",
                "conferenceSolutionKey": {"type": "hangoutsMeet"},
            }
        },
    }

    service = _service(s)
    event = (
        service.events()
        .insert(
            calendarId=s.google_calendar_id,
            body=event_body,
            # "all" emails the recruiter the invite; "none" creates the event silently
            # so nothing leaves your account until you confirm (set BOOKING_SEND_INVITES=false).
            sendUpdates="all" if s.booking_send_invites else "none",
            conferenceDataVersion=1,
        )
        .execute()
    )
    return {
        "event_id": event.get("id"),
        "html_link": event.get("htmlLink"),
        "meet_link": event.get("hangoutLink"),
        "start": start.isoformat(),
        "end": end.isoformat(),
        "label": _label(start, end),
    }
