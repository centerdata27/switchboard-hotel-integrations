"""In-room device webhooks (TV controllers, thermostats, leak sensors).

Every webhook is signed with HMAC-SHA256 using a secret shared with the device
platform. Anything with a missing or wrong signature is rejected before it is
parsed, so nobody can fake a "leak in 907" alert.
"""

from __future__ import annotations

import hashlib
import hmac
import json


def sign(body: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def verify_signature(body: bytes, header: str | None, secret: str) -> bool:
    if not header or not secret:
        return False
    return hmac.compare_digest(sign(body, secret), header.strip())


def parse_webhook(body: bytes) -> dict:
    data = json.loads(body)
    if not isinstance(data, dict) or "device_id" not in data:
        raise ValueError("not a device event")
    return data
