"""Sinks: hand each incident to the system its team already works in.

IT incidents become Playbook tickets. Everything else becomes an InTell request
on that team's lane. Without the URLs set, deliveries go to a local outbox so
the demo runs offline.
"""

from __future__ import annotations

import os

import httpx

from .models import Incident
from .retry import RetryableError, with_retry


def _post(url: str, payload: dict, token: str | None = None) -> dict:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        r = httpx.post(url, json=payload, headers=headers, timeout=5.0)
    except httpx.TransportError as exc:
        raise RetryableError(str(exc)) from exc
    if r.status_code == 429 or r.status_code >= 500:
        raise RetryableError(f"HTTP {r.status_code}", retry_after=float(r.headers.get("Retry-After", 0)) or None)
    r.raise_for_status()
    try:
        return r.json()
    except ValueError:
        return {}


def to_playbook(inc: Incident) -> dict:
    return {
        "source": "Switchboard",
        "external_id": inc.id,
        "room": inc.room,
        "title": inc.summary,
        "category": inc.category,
        "priority": inc.priority,
        "signals": [{"source": e.source, "ref": e.source_ref, "at": e.occurred_at} for e in inc.events],
    }


def to_intell(inc: Incident) -> dict:
    return {"message": inc.summary, "room": inc.room, "guest_name": None}


class Outbox:
    def __init__(self):
        self.items: list[dict] = []

    def deliver(self, inc: Incident, route: str, sleep=None) -> dict:
        if route == "playbook":
            url, token, payload = os.getenv("PLAYBOOK_API_URL"), os.getenv("PLAYBOOK_API_TOKEN"), to_playbook(inc)
        else:
            url, token, payload = os.getenv("INTELL_API_URL"), None, to_intell(inc)
        if not url:
            self.items.append({"route": route, "incident": inc.id, "payload": payload})
            return {"route": route, "mode": "outbox", "status": "queued"}
        kwargs = {"sleep": sleep} if sleep else {}
        try:
            data = with_retry(lambda: _post(url, payload, token), **kwargs)
            return {"route": route, "mode": "api", "status": "delivered", "ref": data.get("ticket_id") or data.get("id")}
        except Exception as exc:  # keep it, never drop it
            self.items.append({"route": route, "incident": inc.id, "payload": payload, "error": str(exc)})
            return {"route": route, "mode": "outbox", "status": "retry_pending", "error": str(exc)[:120]}
