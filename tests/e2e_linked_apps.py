"""End-to-end browser test: InTell, Switchboard and Playbook talking through the shared bus.

Serve the three repos side by side under one origin, the way GitHub Pages does, then run it:
  mkdir site && cd site && ln -s ../playbook-service-desk ../intell-guest-requests ../switchboard-hotel-integrations .
  python -m http.server 8099 &
  pip install playwright && playwright install chromium
  python switchboard-hotel-integrations/tests/e2e_linked_apps.py
"""
import os

from playwright.sync_api import sync_playwright

BASE = os.getenv("BASE_URL", "http://localhost:8099")
PB, IT, SB = f"{BASE}/playbook-service-desk/", f"{BASE}/intell-guest-requests/", f"{BASE}/switchboard-hotel-integrations/"
results = []


def check(name, cond):
    results.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name)


with sync_playwright() as p:
    exe = os.getenv("CHROME_PATH")
    browser = p.chromium.launch(**({"executable_path": exe} if exe else {}), args=["--no-sandbox"])
    ctx = browser.new_context(viewport={"width": 1400, "height": 1000})
    errors = []

    pb = ctx.new_page(); pb.on("pageerror", lambda e: errors.append(("playbook", str(e))))
    pb.goto(PB); pb.evaluate("localStorage.clear()"); pb.reload()
    pb.click("#msBtn"); pb.wait_for_timeout(500)

    it = ctx.new_page(); it.on("pageerror", lambda e: errors.append(("intell", str(e))))
    it.goto(IT); it.wait_for_timeout(800)
    it.fill("#msg", "The TV in my room won't turn on"); it.click("#send"); it.wait_for_timeout(1500)
    bus = it.evaluate("JSON.parse(localStorage.getItem('halcyon_bus_v1'))")
    ref = [e for e in bus if e["type"] == "request.created" and e["from"] == "intell"][-1]["data"]["ref"]
    check("InTell shared the guest request on the bus", ref.startswith("PB-"))

    pb.wait_for_timeout(800)
    row = pb.locator("#queue tr", has_text="won't turn on")
    check("Playbook opened a ticket for the InTell request", row.count() == 1)
    check("Playbook shows it came via InTell", "via InTell" in row.first.inner_text())
    tid = row.first.get_attribute("data-id")

    it.wait_for_timeout(600)
    check("InTell shows the Playbook ticket number", f"Playbook {tid}" in it.locator("#board").inner_text())

    row.first.click(); pb.wait_for_timeout(300)
    pb.fill("#fixT", "Switched the TV back to the IPTV input"); pb.click("#resolve"); pb.wait_for_timeout(900)
    board = it.locator("#board").inner_text()
    check("InTell shows it resolved in Playbook", f"Playbook {tid} · resolved" in board)
    check("InTell shows the fix note", "Switched the TV back" in board)
    thread = it.locator("#thread").inner_text()
    check("Guest got a 'taken care of' message", "taken care of" in thread and "IPTV" in thread)

    sb = ctx.new_page(); sb.on("pageerror", lambda e: errors.append(("switchboard", str(e))))
    sb.goto(SB); sb.wait_for_function("document.getElementById('run').textContent.includes('again')", timeout=120000); sb.wait_for_timeout(800)
    pb.wait_for_timeout(800)
    pbq = pb.locator("#queue").inner_text()
    check("Playbook got Switchboard's IT incidents", pbq.count("via Switchboard") == 2)
    check("Merged incident wording arrived", "confirmed by 3 systems" in pbq)
    itb = it.locator("#board").inner_text()
    tech = it.locator(".lane", has_text="In-room technology").inner_text()
    check("InTell lanes got all 8 Switchboard incidents (6 team lanes + 2 mirrored in tech)", itb.count("via Switchboard") == 8 and tech.count("via Switchboard") == 2)
    check("Mirrored IT incidents show their Playbook ticket numbers", tech.count("Playbook T-") >= 3)

    # resolve the Switchboard TV incident in Playbook, check Switchboard shows it
    r2 = pb.locator("#queue tr", has_text="confirmed by 3 systems").filter(has_text="TV").first
    t2 = r2.get_attribute("data-id"); r2.click(); pb.wait_for_timeout(300)
    pb.fill("#fixT", "Reset the TV controller"); pb.click("#resolve"); pb.wait_for_timeout(900)
    check("Switchboard shows the incident resolved in Playbook", f"Resolved in Playbook {t2}" in sb.locator("#incs").inner_text())

    # run Switchboard again: no duplicate tickets
    before = pb.evaluate("JSON.parse(localStorage.getItem('pb3_tickets')).length")
    sb.click("#run"); sb.wait_for_timeout(500); sb.wait_for_function("document.getElementById('run').textContent.includes('again')", timeout=120000); pb.wait_for_timeout(800)
    after = pb.evaluate("JSON.parse(localStorage.getItem('pb3_tickets')).length")
    check("Re-running Switchboard creates no duplicate tickets", before == after)

    # Playbook forwards a ticket to Engineering -> InTell lane; InTell marks done -> Playbook resolved
    pb.reload(); pb.wait_for_timeout(500)
    open_row = pb.locator("#queue tr:not(.isres)").filter(has_text="Front desk says the PMS").first
    open_row.click(); pb.wait_for_timeout(300)
    fid = open_row.get_attribute("data-id")
    pb.select_option("#fwTo", "Engineering"); pb.click("#fwGo"); pb.wait_for_timeout(800)
    eng = it.locator(".lane", has_text="Engineering").inner_text()
    check("Forwarded Playbook ticket appears in InTell's Engineering lane", "via Playbook" in eng and fid in eng)
    it.locator(f".tbtn[data-id='{fid}']").click(); pb.wait_for_timeout(800)
    st = pb.evaluate(f"JSON.parse(localStorage.getItem('pb3_tickets')).find(t=>t.id==='{fid}').status")
    check("Marking it done in InTell resolves it in Playbook", st == "Resolved")

    check("No JavaScript errors on any page", not errors)
    if errors:
        print(errors[:5])
    browser.close()

print(f"\n{sum(ok for _, ok in results)}/{len(results)} checks passed")
