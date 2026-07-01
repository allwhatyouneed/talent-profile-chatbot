"""Tests for the abuse / safety guardrails — no LLM or network calls.

Covers the rate limiter, input cap, email validation, booking quota, and the
no-network rejection branches of the calendar slot validator.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app import ratelimit
from app.config import Settings
from app.google_calendar import is_slot_available
from app.tools import execute_tool

# Dummy calendar creds so calendar_configured is True. The booking paths under test
# all return BEFORE any real Google API call, so the values are never used on the wire.
CAL = dict(enable_calendar=True, google_client_id="x", google_client_secret="y", google_refresh_token="z")


@pytest.fixture(autouse=True)
def _reset_ratelimiter():
    ratelimit._events.clear()
    yield
    ratelimit._events.clear()


# --- Rate limiter ----------------------------------------------------------
def test_chat_rate_limit_blocks_after_limit():
    s = Settings(chat_rate_per_min=3)
    assert [ratelimit.allow_chat("ip1", s) for _ in range(3)] == [True, True, True]
    assert ratelimit.allow_chat("ip1", s) is False  # 4th blocked
    assert ratelimit.allow_chat("ip2", s) is True  # a different client is independent


def test_booking_quota_per_client_and_global():
    s = Settings(bookings_per_day_per_client=2, bookings_per_day_total=3)
    for _ in range(2):
        assert ratelimit.booking_allowed("a", s)
        ratelimit.record_booking("a")
    assert ratelimit.booking_allowed("a", s) is False  # per-client cap hit
    assert ratelimit.booking_allowed("b", s) is True  # b still has room
    ratelimit.record_booking("b")
    assert ratelimit.booking_allowed("b", s) is False  # global cap (3) now hit


# --- Input cap (via the agent entrypoint) ----------------------------------
def test_input_cap_rejects_long_message():
    from app.agent import run_agent

    s = Settings(max_input_chars=50, gemini_api_key="", llm_provider="gemini")
    events = list(run_agent([{"role": "user", "content": "x" * 200}], s, "ip"))
    assert events[0]["type"] == "error"
    assert "too long" in events[0]["message"].lower()


def test_too_many_messages_rejected():
    from app.agent import run_agent

    s = Settings(max_messages=5, gemini_api_key="", llm_provider="gemini")
    history = [{"role": "user", "content": "hi"} for _ in range(6)]
    events = list(run_agent(history, s, "ip"))
    assert events[0]["type"] == "error" and "too long" in events[0]["message"].lower()


def test_oversized_payload_rejected():
    from app.agent import run_agent

    # Two messages each under max_input_chars, but together over max_total_chars.
    s = Settings(
        max_input_chars=10_000, max_total_chars=1000, gemini_api_key="", llm_provider="gemini"
    )
    history = [
        {"role": "user", "content": "x" * 600},
        {"role": "assistant", "content": "y" * 600},
    ]
    events = list(run_agent(history, s, "ip"))
    assert events[0]["type"] == "error" and "too large" in events[0]["message"].lower()


# --- Booking guardrails via execute_tool -----------------------------------
def test_invalid_email_rejected_before_booking():
    s = Settings(**CAL)
    out = execute_tool(
        "book_meeting",
        {"start_iso": "2099-01-05T10:00:00", "recruiter_name": "Bob", "recruiter_email": "nope"},
        s,
        "c",
    )
    assert "email" in out.lower() and "valid" in out.lower()


def test_booking_cap_message_when_quota_exhausted():
    s = Settings(bookings_per_day_total=0, **CAL)
    out = execute_tool(
        "book_meeting",
        {"start_iso": "2099-01-05T10:00:00", "recruiter_name": "Bob", "recruiter_email": "b@acme.com"},
        s,
        "c",
    )
    assert "limit" in out.lower()


# --- Admin endpoint auth ---------------------------------------------------
def test_admin_reindex_forbidden_by_default():
    from fastapi.testclient import TestClient

    from api.main import app

    client = TestClient(app)  # ADMIN_TOKEN blank in env => endpoint disabled
    assert client.post("/admin/reindex").status_code == 403
    assert client.post("/admin/reindex", headers={"X-Admin-Token": "guess"}).status_code == 403


# --- Calendar slot validator (no-network rejection branches) ----------------
def _weekday_at(hour: int, minute: int, s: Settings, days: int = 3) -> str:
    tz = ZoneInfo(s.owner_timezone)
    d = datetime.now(tz) + timedelta(days=days)
    while d.weekday() >= 5:  # roll to a weekday
        d += timedelta(days=1)
    return d.replace(hour=hour, minute=minute, second=0, microsecond=0).isoformat()


def test_slot_rejects_past_time():
    s = Settings(**CAL)
    past = (datetime.now(ZoneInfo(s.owner_timezone)) - timedelta(days=1)).isoformat()
    ok, reason = is_slot_available(past, s)
    assert ok is False and "past" in reason


def test_slot_rejects_outside_working_hours():
    s = Settings(booking_workday_start_hour=9, booking_workday_end_hour=18, **CAL)
    ok, reason = is_slot_available(_weekday_at(7, 0, s), s)  # 07:00
    assert ok is False and "working hours" in reason


def test_slot_rejects_misaligned_time():
    s = Settings(booking_duration_minutes=30, **CAL)
    ok, reason = is_slot_available(_weekday_at(10, 7, s), s)  # 10:07 — off the grid
    assert ok is False and "offered slots" in reason
