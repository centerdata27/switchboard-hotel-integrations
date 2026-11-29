"""Turn a RawRecord from any source into an Event in the common schema.

Everything source-specific (field names, date formats, code tables) comes from
mappings.json. A record that can't be cleaned raises NormalizeError and goes to
the dead-letter queue instead of being guessed at.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

from . import pii
from .models import PRIORITIES, Event, RawRecord

CONFIG_PATH = os.path.join(os.path.dirname(__file__), "mappings.json")


class NormalizeError(ValueError):
    pass


def load_config(path: str = CONFIG_PATH) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def get_path(d: dict, dotted: str):
    """Read 'guest.vip' style paths from nested dicts."""
    cur = d
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


ROOM_RE = re.compile(r"^\s*(?:rm|room|suite)?\s*#?\s*0*(\d{3,4})\s*$", re.I)
ROOM_IN_TEXT = re.compile(r"\b(?:rm|room|suite)\.?\s*#?\s*0*(\d{3,4})\b|\bin\s+0*(\d{3,4})\b", re.I)


def parse_location(value: str | None, text: str = "") -> tuple[str | None, str]:
    """Return (room, location). '0907', 'Rm 907', 'Room907' -> ('907', 'Room 907')."""
    if value is not None and str(value).strip():
        m = ROOM_RE.match(str(value))
        if m:
            return m.group(1), f"Room {m.group(1)}"
        return None, str(value).strip().title()
    m = ROOM_IN_TEXT.search(text or "")
    if m:
        room = m.group(1) or m.group(2)
        return room, f"Room {room}"
    for area in ("lobby", "lounge", "restaurant", "bar", "gym", "spa", "pool"):
        if re.search(rf"\b{area}\b", text or "", re.I):
            return None, area.title()
    raise NormalizeError("no room or location found")


def parse_time(value, formats: list[str], tz: ZoneInfo) -> str:
    if value is None or str(value).strip() == "":
        raise NormalizeError("missing time")
    s = str(value).strip()
    for fmt in formats:
        try:
            if fmt == "iso":
                dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            elif fmt == "rfc2822":
                dt = parsedate_to_datetime(s)
            else:
                dt = datetime.strptime(s, fmt).replace(tzinfo=tz)
            return dt.astimezone(timezone.utc).isoformat(timespec="minutes").replace("+00:00", "Z")
        except (ValueError, TypeError):
            continue
    raise NormalizeError(f"unrecognised time {s!r}")


def categorize(text: str, cfg: dict) -> str:
    t = f" {text.lower()} "
    best, hits = "general", 0
    for cat, rule in cfg["categories"].items():
        n = sum(1 for kw in rule["keywords"] if kw in t)
        if n > hits:
            best, hits = cat, n
    return best


def bump(priority: str) -> str:
    i = PRIORITIES.index(priority)
    return PRIORITIES[max(0, i - 1)]


def at_least(priority: str, floor: str | None) -> str:
    if floor and PRIORITIES.index(floor) < PRIORITIES.index(priority):
        return floor
    return priority


def normalize(rec: RawRecord, cfg: dict) -> Event:
    scfg = cfg["sources"].get(rec.source)
    if scfg is None:
        raise NormalizeError(f"no mapping for source {rec.source!r}")
    f, p = scfg["fields"], rec.payload
    tz = ZoneInfo(cfg["hotel_timezone"])

    # 1. Text and category
    if rec.source == "iot":
        tmap = scfg["type_map"].get(p.get(f["type"]))
        if not tmap:
            raise NormalizeError(f"unknown device event type {p.get(f['type'])!r}")
        text, category, priority = tmap["text"], tmap["category"], tmap["priority"]
    else:
        text = str(get_path(p, f["text"]) or "").strip()
        if not text:
            raise NormalizeError("empty description")
        full = text + " " + str(get_path(p, f.get("body", "")) or "") if f.get("body") else text
        category = categorize(full, cfg)
        priority = scfg.get("default_priority", "P3")
        raw_pri = get_path(p, f["priority"]) if "priority" in f else None
        if raw_pri is not None:
            mapped = scfg.get("priority_map", {}).get(str(raw_pri).strip().lower())
            if mapped is None:
                raise NormalizeError(f"unrecognised priority {raw_pri!r}")
            priority = mapped
        for kw, pr in scfg.get("priority_keywords", {}).items():
            if kw in full.lower():
                priority = at_least(priority, pr)

    # 2. Where and when
    room_val = get_path(p, f["room"]) if "room" in f else None
    search_text = text + " " + str(get_path(p, f.get("body", "")) or "")
    room, location = parse_location(room_val, search_text)
    occurred = parse_time(get_path(p, f["time"]), scfg["time_formats"], tz)

    # 3. Who owns it
    dept = None
    if "dept" in f and get_path(p, f["dept"]):
        dept = scfg.get("dept_map", {}).get(str(get_path(p, f["dept"])).strip())
    dept = dept or cfg["categories"].get(category, {}).get("department") or scfg.get("dept_default") or "front_desk"

    # 4. How urgent
    priority = at_least(priority, cfg["categories"].get(category, {}).get("min_priority"))
    vip = bool(get_path(p, f["vip"])) if "vip" in f else ("vip" in search_text.lower())
    if vip and cfg.get("vip_bump") and "vip" in f:  # only trust a structured VIP flag
        priority = bump(priority)

    # 5. Strip personal data
    names = [str(get_path(p, k)) for k in scfg.get("pii_fields", []) if get_path(p, k) and "name" in k.lower()]
    names += [str(get_path(p, k)) for k in scfg.get("pii_fields", []) if get_path(p, k) and "name" not in k.lower() and not re.search(r"\d", str(get_path(p, k)))]
    summary, n_red = pii.redact(text, names)
    if rec.source == "inbox":
        body_clean, n_body = pii.redact(str(p.get("body", "")), names + _names_from_text(p.get("body", "")))
        n_red += n_body
        summary = summary if len(summary) > 20 else f"{summary}: {body_clean[:80]}"

    eid = "EV-" + hashlib.sha1(f"{rec.source}|{rec.ref}".encode()).hexdigest()[:8].upper()
    return Event(id=eid, source=rec.source, source_ref=rec.ref, occurred_at=occurred, room=room,
                 location=location, category=category, department=dept, priority=priority,
                 summary=summary, vip=vip, redactions=n_red)


def _names_from_text(body: str) -> list[str]:
    """Catch 'guest Maria Lopez' style mentions in free text (two capitalised words after 'guest')."""
    return [m.group(1) for m in re.finditer(r"\bguest\s+([A-Z][a-z]+ [A-Z][a-z]+)", body or "")]
