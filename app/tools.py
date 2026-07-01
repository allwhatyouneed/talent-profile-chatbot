"""Tool definitions (Anthropic schema) and their server-side execution.

Three tools:
  - search_profile   : RAG over the CV + notes (always available)
  - get_availability : open calendar slots (only if calendar configured)
  - book_meeting     : create an event + invite the recruiter (only if configured)
"""
from __future__ import annotations

import json
import logging
import re

from . import google_calendar as gcal
from . import ratelimit
from .config import Settings, get_settings
from .retriever import format_passages, search

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
logger = logging.getLogger("talent_bot")

SEARCH_PROFILE = {
    "name": "search_profile",
    "description": (
        "Search the candidate's CV and professional notes for information relevant to the "
        "recruiter's question. Call this before answering any question about the candidate's "
        "experience, skills, projects, education, achievements, or work preferences. Pass a "
        "focused natural-language query describing what you need."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "What to look up, e.g. 'machine learning projects with Python and AWS'.",
            }
        },
        "required": ["query"],
    },
}

GET_AVAILABILITY = {
    "name": "get_availability",
    "description": (
        "Return a list of open meeting slots in the candidate's calendar over the next couple of "
        "weeks, during working hours. Use this when the recruiter wants to schedule a call."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "days_ahead": {
                "type": "integer",
                "description": "How many days ahead to look (optional; defaults to the configured window).",
            }
        },
        "required": [],
    },
}

BOOK_MEETING = {
    "name": "book_meeting",
    "description": (
        "Book a meeting on the candidate's calendar and email a Google Meet invite to the "
        "recruiter. Only call this once you have confirmed the recruiter's full name, email "
        "address, and a specific start time chosen from get_availability."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "start_iso": {
                "type": "string",
                "description": "ISO-8601 start time of the chosen slot (use the exact 'start' value from get_availability).",
            },
            "recruiter_name": {"type": "string", "description": "The recruiter's full name."},
            "recruiter_email": {"type": "string", "description": "The recruiter's email address."},
            "topic": {
                "type": "string",
                "description": "Optional short description of what the meeting is about / the role.",
            },
        },
        "required": ["start_iso", "recruiter_name", "recruiter_email"],
    },
}


def tool_specs(s: Settings | None = None) -> list[dict]:
    s = s or get_settings()
    specs = [SEARCH_PROFILE]
    if s.calendar_configured:
        specs += [GET_AVAILABILITY, BOOK_MEETING]
    return specs


def execute_tool(
    name: str, payload: dict, s: Settings | None = None, client_id: str = "anon"
) -> str:
    """Run a tool and return a string result for the model. Never raises."""
    s = s or get_settings()
    try:
        if name == "search_profile":
            passages = search(payload["query"], s)
            return format_passages(passages)

        if name == "get_availability":
            if not s.calendar_configured:
                return "Calendar booking is not available right now."
            slots = gcal.suggest_slots(s, days_ahead=payload.get("days_ahead"))
            if not slots:
                return "No open slots were found in the next couple of weeks."
            return json.dumps({"available_slots": slots}, ensure_ascii=False)

        if name == "book_meeting":
            if not s.calendar_configured:
                return "Calendar booking is not available right now."

            # 1. Validate the recruiter's email.
            email = str(payload.get("recruiter_email", "")).strip()
            if not _EMAIL_RE.match(email):
                return "That email address doesn't look valid — please ask for a valid one before booking."

            # 2. Enforce the daily booking quota (abuse / calendar-spam protection).
            if not ratelimit.booking_allowed(client_id, s):
                return (
                    "The meeting-booking limit has been reached for now. Please email "
                    f"{s.owner_email} directly to arrange a time."
                )

            # 3. Re-validate the slot against the live calendar (no invented times).
            ok, reason = gcal.is_slot_available(payload["start_iso"], s)
            if not ok:
                return (
                    f"That time can't be booked ({reason}). Call get_availability and choose "
                    "one of the open slots it returns."
                )

            # 4. Book it, then consume one booking from the quota.
            result = gcal.book_meeting(
                start_iso=payload["start_iso"],
                recruiter_name=str(payload.get("recruiter_name", "")).strip(),
                recruiter_email=email,
                summary=None,
                notes=payload.get("topic"),
                s=s,
            )
            ratelimit.record_booking(client_id)
            return json.dumps({"booked": True, **result}, ensure_ascii=False)

        return f"Unknown tool: {name}"
    except Exception:  # log details server-side; return a non-leaky message to the model
        logger.exception("Tool '%s' failed", name)
        return f"The '{name}' tool encountered an error. Please try again or contact {s.owner_email}."
