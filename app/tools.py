"""Tool definitions (Anthropic schema) and their server-side execution.

Three tools:
  - search_profile   : RAG over the CV + notes (always available)
  - get_availability : open calendar slots (only if calendar configured)
  - book_meeting     : create an event + invite the recruiter (only if configured)
"""
from __future__ import annotations

import json

from . import google_calendar as gcal
from .config import Settings, get_settings
from .retriever import format_passages, search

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


def execute_tool(name: str, payload: dict, s: Settings | None = None) -> str:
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
            result = gcal.book_meeting(
                start_iso=payload["start_iso"],
                recruiter_name=payload["recruiter_name"],
                recruiter_email=payload["recruiter_email"],
                summary=None,
                notes=payload.get("topic"),
                s=s,
            )
            return json.dumps({"booked": True, **result}, ensure_ascii=False)

        return f"Unknown tool: {name}"
    except Exception as exc:  # surfaced back to the model so it can recover gracefully
        return f"The tool '{name}' failed: {exc}"
