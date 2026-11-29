"""Switchboard API.

Run:  uvicorn switchboard.app:app --reload
Docs: http://localhost:8000/docs
"""

from __future__ import annotations

import os

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from .connectors import PMSConnector, verify_signature
from .connectors.iot_webhook import parse_webhook
from .correlate import correlate
from .demo import DATA, DEMO_SECRET, mock_pms_transport, signed_iot_webhooks
from .models import RawRecord
from .normalize import NormalizeError, load_config, normalize
from .pipeline import Report, run
from .sinks import Outbox

app = FastAPI(title="Switchboard", version="0.1.0",
              description="Connects a hotel's existing systems and turns their signals into clean, deduplicated tickets.")
CFG = load_config()
SECRET = os.getenv("WEBHOOK_SECRET", DEMO_SECRET)
STATE: dict = {"report": Report(), "outbox": Outbox()}


class Replay(BaseModel):
    payload: dict


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/docs")


@app.post("/sync")
def sync():
    """Pull from every connected system and rebuild the incident list (sample systems in the demo)."""
    pms = PMSConnector(os.getenv("PMS_BASE_URL", "https://pms.example/api"), os.getenv("PMS_TOKEN", "demo-token"),
                       transport=None if os.getenv("PMS_BASE_URL") else mock_pms_transport(), sleep=lambda s: None)
    STATE["outbox"] = Outbox()
    STATE["report"] = run(pms=pms, workorders_csv=os.path.join(DATA, "workorders.csv"),
                          inbox_dir=os.path.join(DATA, "inbox"), webhooks=signed_iot_webhooks(SECRET),
                          secret=SECRET, cfg=CFG, outbox=STATE["outbox"], sleep=lambda s: None)
    return STATE["report"].summary()


@app.post("/webhooks/iot")
async def iot_webhook(request: Request, x_signature: str | None = Header(None)):
    """Receive one signed device event and fold it into the live incidents."""
    body = await request.body()
    if not verify_signature(body, x_signature, SECRET):
        raise HTTPException(401, "invalid signature")
    try:
        data = parse_webhook(body)
        ev = normalize(RawRecord("iot", data["device_id"], data), CFG)
    except (ValueError, NormalizeError) as exc:
        raise HTTPException(422, str(exc))
    rep: Report = STATE["report"]
    rep.events.append(ev)
    rep.incidents = correlate(rep.events, CFG.get("correlation_window_minutes", 45))
    inc = next(i for i in rep.incidents if ev in i.events)
    return {"event": ev.to_dict(), "incident": inc.to_dict()}


@app.get("/incidents")
def incidents(department: str | None = None):
    items = STATE["report"].incidents
    if department:
        items = [i for i in items if i.department == department]
    return [i.to_dict() for i in sorted(items, key=lambda i: (i.priority, i.first_seen))]


@app.get("/dead-letters")
def dead_letters():
    return [dict(index=n, **d.to_dict()) for n, d in enumerate(STATE["report"].dead_letters)]


@app.post("/dead-letters/{index}/replay")
def replay(index: int, body: Replay):
    """Fix a rejected record by hand and send it through again."""
    rep: Report = STATE["report"]
    if not 0 <= index < len(rep.dead_letters):
        raise HTTPException(404, "no such dead letter")
    dl = rep.dead_letters[index]
    try:
        ev = normalize(RawRecord(dl.source, dl.ref, body.payload), CFG)
    except NormalizeError as exc:
        raise HTTPException(422, f"still invalid: {exc}")
    rep.dead_letters.pop(index)
    rep.events.append(ev)
    rep.incidents = correlate(rep.events, CFG.get("correlation_window_minutes", 45))
    return {"event": ev.to_dict()}


@app.get("/health")
def health():
    return {"connectors": STATE["report"].connector_status, "summary": STATE["report"].summary(),
            "outbox": len(STATE["outbox"].items)}
