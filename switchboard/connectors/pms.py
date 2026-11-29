"""PMS connector: pages through the guest-complaints API, read-only.

Real PMS APIs rate-limit (HTTP 429 with Retry-After), fail now and then (5xx)
and paginate. This client handles all three. In the demo it talks to a mock
transport that serves the JSON files in data/pms/.
"""

from __future__ import annotations

import httpx

from ..models import RawRecord
from ..retry import RetryableError, RetryLog, with_retry


class PMSConnector:
    def __init__(self, base_url: str, token: str, transport: httpx.BaseTransport | None = None,
                 sleep=None, log: RetryLog | None = None):
        self.client = httpx.Client(base_url=base_url, transport=transport, timeout=10.0,
                                   headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
        self.sleep = sleep
        self.log = log or RetryLog()

    def _get_page(self, page: int) -> dict:
        try:
            r = self.client.get("/v1/complaints", params={"page": page, "status": "open"})
        except httpx.TransportError as exc:
            raise RetryableError(f"network error: {exc}") from exc
        if r.status_code == 429:
            raise RetryableError("rate limited (429)", retry_after=float(r.headers.get("Retry-After", "1")))
        if r.status_code >= 500:
            raise RetryableError(f"server error ({r.status_code})")
        r.raise_for_status()  # 401/403/404 are not worth retrying: fail loudly
        return r.json()

    def fetch(self) -> list[RawRecord]:
        records, page = [], 1
        while page:
            kwargs = {"log": self.log, "label": f"pms page {page}"}
            if self.sleep:
                kwargs["sleep"] = self.sleep
            body = with_retry(lambda: self._get_page(page), **kwargs)
            records += [RawRecord("pms", str(item.get("id")), item) for item in body.get("data", [])]
            page = body.get("next_page")
        return records
