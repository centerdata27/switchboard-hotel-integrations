"""Merge events from different systems that describe the same real problem.

Three systems reporting "TV is broken in 1412" within a few minutes should
become one ticket, not three. Two events belong to the same incident when they
share a location and a category and are within the correlation window.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta

from .models import PRIORITIES, Event, Incident

SOURCE_RANK = {"pms": 0, "inbox": 1, "workorders": 2, "iot": 3}  # whose wording reads best to staff


def _t(iso: str) -> datetime:
    return datetime.fromisoformat(iso.replace("Z", "+00:00"))


def correlate(events: list[Event], window_minutes: int = 45) -> list[Incident]:
    window = timedelta(minutes=window_minutes)
    incidents: list[Incident] = []
    for ev in sorted(events, key=lambda e: e.occurred_at):
        match = None
        for inc in incidents:
            if (inc.location == ev.location and inc.category == ev.category
                    and inc.category != "general"
                    and _t(ev.occurred_at) - _t(inc.events[-1].occurred_at) <= window):
                match = inc
                break
        if match is None:
            iid = "INC-" + hashlib.sha1(f"{ev.location}|{ev.category}|{ev.occurred_at}".encode()).hexdigest()[:6].upper()
            match = Incident(id=iid, location=ev.location, room=ev.room, category=ev.category,
                             department=ev.department, priority=ev.priority, summary=ev.summary,
                             first_seen=ev.occurred_at)
            incidents.append(match)
        match.events.append(ev)
        _refresh(match)
    return incidents


def _refresh(inc: Incident) -> None:
    """Recompute the incident from its events: highest priority wins, best wording wins."""
    inc.priority = min((e.priority for e in inc.events), key=PRIORITIES.index)
    best = min(inc.events, key=lambda e: (SOURCE_RANK.get(e.source, 9), e.occurred_at))
    inc.summary = best.summary
    inc.department = best.department
    if len(inc.events) > 1:
        n = len(inc.sources)
        inc.summary = f"{best.summary} (confirmed by {n} system{'s' if n > 1 else ''})"
