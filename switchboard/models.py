"""The common shapes every source is turned into."""

from __future__ import annotations

from dataclasses import dataclass, field, asdict

PRIORITIES = ["P1", "P2", "P3", "P4"]  # P1 is most urgent


@dataclass
class RawRecord:
    """One record exactly as a source gave it, before any cleaning."""
    source: str
    ref: str
    payload: dict


@dataclass
class Event:
    """One cleaned signal from one source, in the common schema."""
    id: str
    source: str
    source_ref: str
    occurred_at: str            # ISO 8601, UTC
    room: str | None            # "1412", or None for public areas
    location: str               # "Room 1412" or "Lobby"
    category: str               # tv, wifi, hvac, leak, ...
    department: str             # it, engineering, housekeeping, front_desk
    priority: str               # P1..P4
    summary: str                # PII already removed
    vip: bool = False
    redactions: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Incident:
    """One real-world problem, built from one or more events across sources."""
    id: str
    location: str
    room: str | None
    category: str
    department: str
    priority: str
    summary: str
    first_seen: str
    events: list[Event] = field(default_factory=list)
    route: str = ""             # playbook or intell
    delivery: dict = field(default_factory=dict)

    @property
    def sources(self) -> list[str]:
        return sorted({e.source for e in self.events})

    def to_dict(self) -> dict:
        d = asdict(self)
        d["sources"] = self.sources
        return d


@dataclass
class DeadLetter:
    """A record that could not be processed, kept so a person can fix and replay it."""
    source: str
    ref: str
    reason: str
    payload: dict

    def to_dict(self) -> dict:
        return asdict(self)
