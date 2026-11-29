"""Sample hotel systems for the demo: a mock PMS API and signed device webhooks."""

from __future__ import annotations

import json
import os

import httpx

from .connectors.iot_webhook import sign

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
DEMO_SECRET = "demo-webhook-secret"


def mock_pms_transport(rate_limit_page: int | None = 2, fail_pages: set[int] | None = None) -> httpx.MockTransport:
    """Serves data/pms/pageN.json. The first request for `rate_limit_page` gets a 429."""
    limited = {"done": False}
    fail_pages = fail_pages or set()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers.get("Authorization") != "Bearer demo-token":
            return httpx.Response(401, json={"error": "unauthorized"})
        page = int(request.url.params.get("page", "1"))
        if page in fail_pages:
            return httpx.Response(503, json={"error": "maintenance"})
        if page == rate_limit_page and not limited["done"]:
            limited["done"] = True
            return httpx.Response(429, headers={"Retry-After": "1"}, json={"error": "slow down"})
        path = os.path.join(DATA, "pms", f"page{page}.json")
        if not os.path.exists(path):
            return httpx.Response(404, json={"error": "no such page"})
        with open(path, encoding="utf-8") as f:
            return httpx.Response(200, json=json.load(f))

    return httpx.MockTransport(handler)


def signed_iot_webhooks(secret: str = DEMO_SECRET) -> list[tuple[bytes, str]]:
    """Each device event as (body, X-Signature header). Events marked _tamper are
    altered after signing, the way a forged or corrupted request would look."""
    with open(os.path.join(DATA, "iot_events.json"), encoding="utf-8") as f:
        events = json.load(f)
    out = []
    for ev in events:
        tamper = ev.pop("_tamper", False)
        body = json.dumps(ev, sort_keys=True).encode()
        header = sign(body, secret)
        if tamper:
            ev["type"] = "leak.detected"  # someone tries to fake a leak alert
            body = json.dumps(ev, sort_keys=True).encode()
        out.append((body, header))
    return out
