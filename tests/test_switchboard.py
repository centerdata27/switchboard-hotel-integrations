import json
import os

import httpx
import pytest
from fastapi.testclient import TestClient

from switchboard.app import app
from switchboard.connectors import PMSConnector, read_workorders, sign, verify_signature
from switchboard.correlate import correlate
from switchboard.demo import DATA, DEMO_SECRET, mock_pms_transport, signed_iot_webhooks
from switchboard.models import RawRecord
from switchboard.normalize import NormalizeError, load_config, normalize, parse_location
from switchboard.pii import redact
from switchboard.pipeline import run

CFG = load_config()
NOSLEEP = lambda s: None  # noqa: E731


def full_run(**kw):
    pms = PMSConnector("https://pms.example/api", "demo-token", transport=kw.pop("transport", mock_pms_transport()), sleep=NOSLEEP)
    return run(pms=pms, workorders_csv=os.path.join(DATA, "workorders.csv"), inbox_dir=os.path.join(DATA, "inbox"),
               webhooks=signed_iot_webhooks(), secret=DEMO_SECRET, sleep=NOSLEEP, **kw)


# --- connectors ---------------------------------------------------------------

def test_pms_retries_after_429_and_reads_every_page():
    pms = PMSConnector("https://pms.example/api", "demo-token", transport=mock_pms_transport(rate_limit_page=2), sleep=NOSLEEP)
    recs = pms.fetch()
    assert len(recs) == 5
    assert any(not a["ok"] and "429" in a["error"] for a in pms.log.attempts)


def test_pms_bad_token_fails_loudly_without_retrying():
    pms = PMSConnector("https://pms.example/api", "wrong", transport=mock_pms_transport(), sleep=NOSLEEP)
    with pytest.raises(httpx.HTTPStatusError):
        pms.fetch()
    assert len(pms.log.attempts) == 0


def test_csv_drops_exact_duplicates():
    recs, dupes = read_workorders(os.path.join(DATA, "workorders.csv"))
    assert dupes == 1 and len(recs) == 5


def test_webhook_signature_rejects_tampered_body():
    body = b'{"device_id":"tv-1","type":"tv.offline"}'
    good = sign(body, "s3cret")
    assert verify_signature(body, good, "s3cret")
    assert not verify_signature(body.replace(b"tv.offline", b"leak.detected"), good, "s3cret")
    assert not verify_signature(body, None, "s3cret")


# --- normalize ------------------------------------------------------------------

@pytest.mark.parametrize("raw,room", [("0907", "907"), ("Rm 907", "907"), ("Room1203", "1203"), (" 1604 ", "1604")])
def test_room_formats_all_clean_to_the_same_value(raw, room):
    assert parse_location(raw)[0] == room


def test_public_area_kept_as_location():
    assert parse_location("Lobby") == (None, "Lobby")


def test_local_time_becomes_utc():
    ev = normalize(RawRecord("pms", "x", {"id": "x", "rm_no": "1412", "complaint_txt": "TV no signal",
                                         "logged": "11/28/2026 21:04", "dept_code": "IT", "guest": {}}), CFG)
    assert ev.occurred_at == "2026-11-29T02:04Z"


def test_leak_is_always_p1_and_vip_bumps_priority():
    leak = normalize(RawRecord("pms", "a", {"rm_no": "907", "complaint_txt": "water dripping from ceiling",
                                           "logged": "11/28/2026 21:04", "dept_code": "ENG", "guest": {}}), CFG)
    assert leak.priority == "P1"
    vip = normalize(RawRecord("pms", "b", {"rm_no": "702", "complaint_txt": "extra pillows",
                                          "logged": "11/28/2026 21:04", "dept_code": "HSK", "guest": {"vip": True}}), CFG)
    assert vip.priority == "P2"


def test_unknown_priority_goes_to_dead_letter_not_a_guess():
    with pytest.raises(NormalizeError):
        normalize(RawRecord("workorders", "w", {"WO #": "w", "Location": "Rm 1", "Problem Desc": "noise",
                                               "Opened (local)": "2026-11-28 9:00 PM", "Pri": "???", "Trade": ""}), CFG)


# --- PII ----------------------------------------------------------------------------

def test_pii_removed_names_phones_emails_cards():
    text, n = redact("Maria Lopez at +1 917 555 0142 or maria.lopez@example.com, card 4111 1111 1111 1111", ["Maria Lopez"])
    assert "Maria" not in text and "917" not in text and "@" not in text and "4111" not in text
    assert n == 4


def test_room_numbers_are_not_mistaken_for_phones():
    assert redact("Guest in 1412 says TV is off")[1] == 0


# --- correlation and the full run -------------------------------------------------

def test_same_problem_from_three_systems_becomes_one_incident():
    rep = full_run()
    tv = [i for i in rep.incidents if i.location == "Room 1412" and i.category == "tv"]
    assert len(tv) == 1 and tv[0].sources == ["inbox", "iot", "pms"]
    assert tv[0].route == "playbook"


def test_full_run_numbers():
    s = full_run().summary()
    assert s == {"raw_records": 17, "duplicates_dropped": 1, "rejected_signatures": 1, "dead_letters": 1,
                 "events": 14, "incidents": 8, "pii_redactions": 4, "retries": 1}


def test_no_pii_leaves_switchboard():
    rep = full_run()
    blob = json.dumps([i.to_dict() for i in rep.incidents])
    for secret in ("Maria", "Lopez", "917 555", "@example.com", "4111"):
        assert secret not in blob


def test_pms_outage_does_not_stop_other_systems():
    rep = full_run(transport=mock_pms_transport(fail_pages={1}))
    assert rep.connector_status["pms"]["ok"] is False
    assert len(rep.incidents) >= 6


def test_events_far_apart_are_not_merged():
    a = normalize(RawRecord("pms", "1", {"rm_no": "1412", "complaint_txt": "TV no signal", "logged": "11/28/2026 09:00",
                                        "dept_code": "IT", "guest": {}}), CFG)
    b = normalize(RawRecord("pms", "2", {"rm_no": "1412", "complaint_txt": "TV no signal", "logged": "11/28/2026 21:00",
                                        "dept_code": "IT", "guest": {}}), CFG)
    assert len(correlate([a, b], 45)) == 2


# --- API ------------------------------------------------------------------------------

def test_api_sync_webhook_and_replay():
    c = TestClient(app)
    assert c.post("/sync").json()["incidents"] == 8
    body = json.dumps({"device_id": "tv-1412", "type": "tv.offline", "room": "1412", "ts": "2026-11-29T02:20:00Z"}).encode()
    r = c.post("/webhooks/iot", content=body, headers={"X-Signature": sign(body, DEMO_SECRET)})
    assert r.status_code == 200 and len(r.json()["incident"]["events"]) == 4
    assert c.post("/webhooks/iot", content=body, headers={"X-Signature": "sha256=bad"}).status_code == 401
    dl = c.get("/dead-letters").json()[0]
    fixed = dict(dl["payload"], **{"Location": "Rm 1105", "Opened (local)": "2026-11-28 9:50 PM", "Pri": "3"})
    assert c.post(f"/dead-letters/{dl['index']}/replay", json={"payload": fixed}).status_code == 200
    assert c.get("/dead-letters").json() == []
