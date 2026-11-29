"""IT inbox connector: reads emails (.eml files here; IMAP or Microsoft Graph in production)."""

from __future__ import annotations

import os
from email import policy
from email.parser import BytesParser

from ..models import RawRecord


def read_inbox(folder: str) -> list[RawRecord]:
    records = []
    for name in sorted(os.listdir(folder)):
        if not name.endswith(".eml"):
            continue
        with open(os.path.join(folder, name), "rb") as f:
            msg = BytesParser(policy=policy.default).parse(f)
        body = msg.get_body(preferencelist=("plain",))
        payload = {
            "message_id": str(msg["Message-ID"] or name).strip("<>"),
            "subject": str(msg["Subject"] or ""),
            "from": str(msg["From"] or ""),
            "date": str(msg["Date"] or ""),
            "body": body.get_content().strip() if body else "",
        }
        records.append(RawRecord("inbox", payload["message_id"], payload))
    return records
