"""Work-order connector: reads the nightly CSV export from the engineering system.

Exports like this are messy: exact duplicate rows, blank cells, mixed date
formats. Exact duplicates are dropped here; everything else is left for
normalize() to clean or reject.
"""

from __future__ import annotations

import csv
import hashlib

from ..models import RawRecord


def read_workorders(path: str) -> tuple[list[RawRecord], int]:
    """Return (records, duplicates_dropped)."""
    records, seen, dupes = [], set(), 0
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            row = {k.strip(): (v or "") for k, v in row.items() if k}
            key = hashlib.sha1("|".join(f"{k}={row[k].strip()}" for k in sorted(row)).encode()).hexdigest()
            if key in seen:
                dupes += 1
                continue
            seen.add(key)
            records.append(RawRecord("workorders", row.get("WO #", "").strip() or f"row-{len(records) + 1}", row))
    return records, dupes
