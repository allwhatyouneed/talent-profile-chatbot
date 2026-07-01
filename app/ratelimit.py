"""Tiny in-memory sliding-window rate limiter.

Keyed by an opaque client id (IP for the FastAPI backend, Streamlit session id for
in-process mode). Good enough for a single-instance deploy (Streamlit Cloud, one
uvicorn worker). For a multi-instance deploy, swap the store for Redis — the public
function surface (allow_chat / booking_allowed / record_booking) would stay the same.
"""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from .config import Settings

_DAY = 86400.0
_SWEEP_THRESHOLD = 10_000  # sweep stale keys once the table grows past this
_lock = threading.Lock()
_events: dict[str, deque[float]] = defaultdict(deque)


def _prune(dq: deque[float], window: float, now: float) -> None:
    cutoff = now - window
    while dq and dq[0] < cutoff:
        dq.popleft()


def _sweep_locked(now: float) -> None:
    """Drop keys whose events have all aged out (bounds memory under IP rotation).

    Uses the widest window (a day) as the cutoff; anything older is dead regardless
    of which limiter wrote it. Caller must hold _lock.
    """
    if len(_events) <= _SWEEP_THRESHOLD:
        return
    cutoff = now - _DAY
    for key in [k for k, dq in _events.items() if not dq or dq[-1] < cutoff]:
        del _events[key]


def _hit(key: str, limit: int, window: float) -> bool:
    """Record an event and return True if still within `limit` over `window`."""
    now = time.time()
    with _lock:
        _sweep_locked(now)
        dq = _events[key]
        _prune(dq, window, now)
        if len(dq) >= limit:
            return False
        dq.append(now)
        return True


def _count(key: str, window: float) -> int:
    now = time.time()
    with _lock:
        dq = _events[key]
        _prune(dq, window, now)
        return len(dq)


# --- Public surface --------------------------------------------------------
def allow_chat(client_id: str, s: Settings) -> bool:
    return _hit(f"chat:{client_id}", s.chat_rate_per_min, 60.0)


def booking_allowed(client_id: str, s: Settings) -> bool:
    """Check (without consuming) whether another booking is permitted."""
    per_client = _count(f"book:{client_id}", _DAY) < s.bookings_per_day_per_client
    global_ok = _count("book:__global__", _DAY) < s.bookings_per_day_total
    return per_client and global_ok


def record_booking(client_id: str) -> None:
    """Consume one booking against the per-client and global daily quotas."""
    now = time.time()
    with _lock:
        _events[f"book:{client_id}"].append(now)
        _events["book:__global__"].append(now)
