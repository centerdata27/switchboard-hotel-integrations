"""The Switchboard pipeline: collect -> verify -> normalize -> correlate -> deliver.

Every step is recorded in a trace, so a person (or the live demo) can see what
happened to each record and why.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from .connectors import PMSConnector, read_inbox, read_workorders, verify_signature
from .connectors.iot_webhook import parse_webhook
from .correlate import correlate
from .models import DeadLetter, Event, Incident, RawRecord
from .normalize import NormalizeError, load_config, normalize
from .retry import RetryLog
from .sinks import Outbox


@dataclass
class Report:
    raw: int = 0
    duplicates: int = 0
    rejected: int = 0
    events: list[Event] = field(default_factory=list)
    incidents: list[Incident] = field(default_factory=list)
    dead_letters: list[DeadLetter] = field(default_factory=list)
    retries: list[dict] = field(default_factory=list)
    trace: list[dict] = field(default_factory=list)
    connector_status: dict = field(default_factory=dict)
    raw_payloads: dict = field(default_factory=dict)

    def summary(self) -> dict:
        return {
            "raw_records": self.raw,
            "duplicates_dropped": self.duplicates,
            "rejected_signatures": self.rejected,
            "dead_letters": len(self.dead_letters),
            "events": len(self.events),
            "incidents": len(self.incidents),
            "pii_redactions": sum(e.redactions for e in self.events),
            "retries": sum(1 for r in self.retries if not r["ok"]),
        }

    def to_dict(self) -> dict:
        return {
            "summary": self.summary(),
            "connector_status": self.connector_status,
            "events": [e.to_dict() for e in self.events],
            "incidents": [i.to_dict() for i in self.incidents],
            "dead_letters": [d.to_dict() for d in self.dead_letters],
            "retries": self.retries,
            "trace": self.trace,
            "raw_payloads": self.raw_payloads,
        }


def run(*, pms: PMSConnector | None, workorders_csv: str | None, inbox_dir: str | None,
        webhooks: list[tuple[bytes, str]], secret: str, cfg: dict | None = None,
        outbox: Outbox | None = None, sleep=None) -> Report:
    cfg = cfg or load_config()
    outbox = outbox or Outbox()
    rep = Report()
    raw: list[RawRecord] = []

    def step(stage, source, ref, outcome, detail=""):
        rep.trace.append({"stage": stage, "source": source, "ref": ref, "outcome": outcome, "detail": detail})

    # 1. Collect from each system. One broken connector must not stop the others.
    if pms is not None:
        recs, error = [], None
        try:
            recs = pms.fetch()
        except Exception as exc:
            error = str(exc)[:160]
        for r in pms.log.attempts:
            rep.retries.append({"source": "pms", **r})
            if not r["ok"]:
                step("collect", "pms", r["label"], "retry", f"{r['error']}; waiting {r['wait_s']:g}s")
        if error:
            rep.connector_status["pms"] = {"ok": False, "error": error}
            step("collect", "pms", "-", "connector_down", f"{error}. Other systems carry on.")
        else:
            raw += recs
            rep.connector_status["pms"] = {"ok": True, "records": len(recs)}
            for r in recs:
                step("collect", "pms", r.ref, "ok")
    if workorders_csv:
        recs, dupes = read_workorders(workorders_csv)
        raw += recs
        rep.duplicates += dupes
        rep.connector_status["workorders"] = {"ok": True, "records": len(recs), "duplicates_dropped": dupes}
        for r in recs:
            step("collect", "workorders", r.ref, "ok")
        if dupes:
            step("collect", "workorders", "-", "duplicate", f"{dupes} exact duplicate row(s) dropped")
    if inbox_dir:
        recs = read_inbox(inbox_dir)
        raw += recs
        rep.connector_status["inbox"] = {"ok": True, "records": len(recs)}
        for r in recs:
            step("collect", "inbox", r.ref, "ok")
    accepted = 0
    for body, header in webhooks:
        if not verify_signature(body, header, secret):
            rep.rejected += 1
            step("verify", "iot", _device(body), "rejected", "signature does not match the body")
            continue
        data = parse_webhook(body)
        raw.append(RawRecord("iot", data["device_id"], data))
        accepted += 1
        step("verify", "iot", data["device_id"], "ok", "signature valid")
    rep.connector_status["iot"] = {"ok": True, "records": accepted, "rejected": rep.rejected}
    rep.raw = len(raw) + rep.duplicates + rep.rejected

    # 2. Normalize into the common schema; anything unclear goes to the dead-letter queue.
    for rec in raw:
        rep.raw_payloads[f"{rec.source}|{rec.ref}"] = rec.payload
        try:
            ev = normalize(rec, cfg)
            rep.events.append(ev)
            step("normalize", rec.source, rec.ref, "ok",
                 f"{ev.location} · {ev.category} · {ev.priority}" + (f" · {ev.redactions} PII removed" if ev.redactions else ""))
        except NormalizeError as exc:
            rep.dead_letters.append(DeadLetter(rec.source, rec.ref, str(exc), rec.payload))
            step("normalize", rec.source, rec.ref, "dead_letter", str(exc))

    # 3. Correlate events from different systems into incidents.
    rep.incidents = correlate(rep.events, cfg.get("correlation_window_minutes", 45))
    for inc in rep.incidents:
        step("correlate", ",".join(inc.sources), inc.id, "merged" if len(inc.events) > 1 else "single",
             f"{len(inc.events)} event(s) -> {inc.location} {inc.category} {inc.priority}")

    # 4. Deliver each incident to its team's system.
    for inc in sorted(rep.incidents, key=lambda i: (i.priority, i.first_seen)):
        inc.route = cfg["routes"].get(inc.department, "intell")
        inc.delivery = outbox.deliver(inc, inc.route, sleep=sleep)
        step("deliver", inc.route, inc.id, inc.delivery["status"], inc.summary)
    return rep


def _device(body: bytes) -> str:
    try:
        return json.loads(body).get("device_id", "?")
    except ValueError:
        return "?"
