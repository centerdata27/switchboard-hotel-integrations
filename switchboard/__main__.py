"""Run the pipeline on the sample hotel systems.

  python -m switchboard                 # print a summary
  python -m switchboard --trace out.json   # also write the full trace (used by the live demo)
  python -m switchboard --pms-down      # see what happens when the PMS API is down
"""

import argparse
import json
import os

from .connectors import PMSConnector
from .demo import DATA, DEMO_SECRET, mock_pms_transport, signed_iot_webhooks
from .pipeline import run

ap = argparse.ArgumentParser()
ap.add_argument("--trace", help="write the full JSON report here")
ap.add_argument("--pms-down", action="store_true", help="simulate a PMS outage")
args = ap.parse_args()

transport = mock_pms_transport(fail_pages={1, 2} if args.pms_down else None)
pms = PMSConnector("https://pms.example/api", "demo-token", transport=transport, sleep=lambda s: None)
rep = run(pms=pms, workorders_csv=os.path.join(DATA, "workorders.csv"), inbox_dir=os.path.join(DATA, "inbox"),
          webhooks=signed_iot_webhooks(), secret=DEMO_SECRET, sleep=lambda s: None)

s = rep.summary()
print(f"\nSwitchboard run: {s['raw_records']} raw records from 4 systems -> {s['incidents']} incidents")
print("=" * 60)
for k, v in s.items():
    print(f"  {k.replace('_', ' '):<22} {v}")
print("\nIncidents:")
for inc in sorted(rep.incidents, key=lambda i: (i.priority, i.first_seen)):
    print(f"  {inc.priority}  {inc.location:<10} {inc.category:<11} -> {inc.route:<8} [{', '.join(inc.sources)}]")
    print(f"      {inc.summary}")
if rep.dead_letters:
    print("\nDead-letter queue:")
    for d in rep.dead_letters:
        print(f"  {d.source}:{d.ref}  {d.reason}")
if args.trace:
    with open(args.trace, "w", encoding="utf-8") as f:
        json.dump(rep.to_dict(), f, indent=1)
    print(f"\nTrace written to {args.trace}")
