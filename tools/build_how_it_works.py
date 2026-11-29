"""Builds how-it-works.html from the real code, so line numbers always match.

Run from the repo root:  python tools/build_how_it_works.py
"""

import html
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def lines_of(path):
    with open(os.path.join(ROOT, path), encoding="utf-8") as f:
        return f.read().split("\n")


def find(path, text, after=1):
    for i, line in enumerate(lines_of(path), 1):
        if i >= after and text in line:
            return i
    raise ValueError(f"{text!r} not found in {path}")


def code(path, start_text, end_text, highlights):
    src = lines_of(path)
    a = find(path, start_text)
    b = find(path, end_text, a)
    hl = set()
    for t in highlights:
        for i in range(a, b + 1):
            if t in src[i - 1]:
                hl.add(i)
                break
        else:
            raise ValueError(f"highlight {t!r} not in {path} {a}-{b}")
    rows = "".join(f'<span{" class=hl" if i in hl else ""}><i>{i}</i>{html.escape(src[i - 1]) or " "}</span>'
                   for i in range(a, b + 1))
    return f'<div class="cap">{path} · lines {a}–{b}</div><pre class="code" tabindex="0">{rows}</pre>'


P, W, N, X, C, D, S = ("switchboard/connectors/pms.py", "switchboard/connectors/iot_webhook.py", "switchboard/normalize.py",
                       "switchboard/pii.py", "switchboard/correlate.py", "switchboard/pipeline.py", "switchboard/sinks.py")
M = "switchboard/mappings.json"

SECTIONS = [
    ("collect", "Step 1", "Collect from the PMS, politely", "Real APIs rate-limit, fail and paginate. The connector handles all three.",
     code(P, "def _get_page", "        return records",
          ["if r.status_code == 429:", "if r.status_code >= 500:", "r.raise_for_status()", "body = with_retry(", 'page = body.get("next_page")']),
     """<ul class="notes"><li>A <b>429</b> (rate limited) or <b>5xx</b> error is retried after waiting, using the API's own <code>Retry-After</code> when it sends one.</li>
<li>A <b>401 or 404</b> is not retried. A wrong token won't fix itself, so it fails loudly.</li>
<li>If the PMS stays down, the pipeline marks it down and <b>the other systems carry on</b>. Try "PMS outage" in the demo.</li>
<li>The CSV and email connectors are simpler: the CSV one drops exact duplicate rows, the email one reads <code>.eml</code> files (IMAP or Microsoft Graph in production).</li></ul>"""),
    ("verify", "Step 2", "Block forged device alerts", "Every webhook carries an HMAC signature. No match, no entry.",
     code(W, "def sign(", "    return hmac.compare_digest", ["hmac.new(", "if not header or not secret:", "hmac.compare_digest"]),
     """<ul class="notes"><li>The device platform signs each message with a secret only it and Switchboard know.</li>
<li>In the sample data someone changes a signed "TV offline" into a fake <b>"leak detected"</b>. The body no longer matches its signature, so it is blocked before it's even parsed.</li>
<li><code>compare_digest</code> compares in constant time, so the signature can't be guessed by timing responses.</li></ul>"""),
    ("map", "Step 3", "Map every system to one schema", "Field names and code tables live in a config file, not in the code.",
     code(M, '"workorders": {', '      "priority_map"', ['"fields":', '"time_formats":', '"dept_map":', '"priority_map"']) +
     '<div style="height:14px"></div>' +
     code(N, "def parse_location", '    raise NormalizeError("no room or location found")', ["ROOM_RE.match", "return None, str(value).strip().title()", "raise NormalizeError"]),
     """<div class="ex"><p class="exh">Four systems, one room</p><table><thead><tr><th>System</th><th>Wrote</th><th>Became</th></tr></thead><tbody>
<tr><td>PMS</td><td><code>"0907"</code></td><td>Room 907</td></tr><tr><td>Work orders</td><td><code>"Rm 907"</code></td><td>Room 907</td></tr>
<tr><td>Devices</td><td><code>"907"</code></td><td>Room 907</td></tr><tr><td>Work orders</td><td><code>"Room1203"</code></td><td>Room 1203</td></tr></tbody></table>
<p class="arrow">Times in three formats become UTC. Priorities like <code>urgent</code>, <code>2</code> and <code>Low</code> become P1 to P4.</p></div>
<p class="tip">Onboarding a new hotel means editing <code>mappings.json</code>. A value Switchboard doesn't recognise, like priority <code>???</code>, goes to the dead-letter queue for a person, never a guess.</p>"""),
    ("pii", "Step 4", "Remove guest personal data", "Nothing with a guest's name, phone, email or card leaves Switchboard.",
     code(X, "def redact(", "    return text, count", ["CARD.sub(card_sub, text)", "_luhn_ok(digits)", 'sub(EMAIL, "[email]"', 'sub(PHONE, "[phone]"', '"[guest]"']),
     """<ul class="notes"><li>Card numbers are checked with the <b>Luhn checksum</b>, so a room number or an order number isn't mistaken for a card.</li>
<li>Names come from the structured fields each system already has (like the PMS <code>guest.name</code>), plus "guest First Last" in free text.</li>
<li>A test fails the build if any guest name, phone, email or card shows up in what Switchboard sends.</li></ul>"""),
    ("merge", "Step 5", "Merge the same problem across systems", "Three systems reporting one broken TV should be one ticket.",
     code(C, "def correlate(", "    return incidents", ["inc.location == ev.location and inc.category == ev.category", "<= window", "match.events.append(ev)"]) +
     '<div style="height:14px"></div>' + code(C, "def _refresh", '        inc.summary = f"', ["min((e.priority", "SOURCE_RANK.get"]),
     """<div class="ex"><p class="exh">Room 1412, Saturday night</p><table><thead><tr><th>Time</th><th>System</th><th>Said</th></tr></thead><tbody>
<tr><td>21:02</td><td>Devices</td><td>TV controller reports the TV offline</td></tr><tr><td>21:04</td><td>PMS</td><td>Guest says TV shows No signal (VIP)</td></tr>
<tr><td>21:06</td><td>IT inbox</td><td>URGENT - TV not working rm 1412</td></tr></tbody></table>
<p class="arrow">→ <b>One P2 Playbook ticket</b>, worded the way the PMS wrote it, "confirmed by 3 systems".</p></div>"""),
    ("deliver", "Step 6", "Deliver to the team's own system", "IT goes to Playbook. Everyone else goes to their lane in InTell.",
     code(S, "    def deliver(self", '            return {"route": route, "mode": "outbox", "status": "retry_pending"', ['if route == "playbook":', "if not url:", "with_retry(lambda: _post(", "except Exception as exc:"]),
     """<ul class="notes"><li>Where each department goes is one line of config: <code>"routes": {"it": "playbook", ...}</code>.</li>
<li>A delivery that keeps failing is <b>kept in the outbox</b> for retry, never dropped.</li>
<li>Without URLs set, deliveries go to a local outbox, so the whole pipeline runs offline for demos and tests.</li></ul>"""),
]

QA = [
    ("Why not just replace the old systems with one new one?",
     "Hotels have years of process, training and contracts built around their PMS and work-order tools. Ripping them out is slow and risky. Switchboard reads from them, read-only, and adds value on top. That's the forward deployed approach: meet the customer where their data already lives."),
    ("How do you add a new system?",
     "Write a connector that returns RawRecords (usually 20 to 40 lines), then add its field names and code tables to mappings.json. The normalize, merge and deliver steps don't change."),
    ("What happens to records Switchboard can't understand?",
     "They go to the dead-letter queue with the reason, and the raw record is kept. A person can fix the values and replay it through POST /dead-letters/{id}/replay, or with the Fix and replay button in the demo."),
    ("Couldn't merging hide two real problems?",
     "It only merges when the location and the problem category match within 45 minutes, and the window is configurable. Every original signal stays attached to the incident, so staff can see all three reports behind the one ticket."),
    ("How do you know it works?",
     "20 automated tests cover each connector, room and time parsing, PII removal, signature checks, merging, an outage, and the API. One test pins the full run: 17 raw records, 1 duplicate, 1 forged webhook, 1 dead letter, 8 incidents, 4 personal details removed, 1 retry."),
    ("What would you do first at a real hotel?",
     "Sit with IT, engineering and the front desk for a shift, get read-only access to one system, and run Switchboard in shadow mode next to the current process for two weeks, measuring how many duplicate tickets it would have merged before turning on delivery."),
]


def build():
    qa = "".join(f'<details><summary><span class="qn">Q{i}</span>{html.escape(q)}</summary><p>{html.escape(a)}</p></details>'
                 for i, (q, a) in enumerate(QA, 1))
    secs = "".join(f'<section class="band sec" id="{sid}"><div class="wrap"><p class="kick">{k}</p><h2>{t}</h2><p class="lede">{lede}</p>{c}{notes}</div></section>'
                   for sid, k, t, lede, c, notes in SECTIONS)
    nav = "".join(f'<a href="#{sid}">{i}. {t}</a>' for i, (sid, _, t, *_r) in enumerate(SECTIONS, 1))
    flow = '<span class="ar" aria-hidden="true">→</span>'.join(
        f'<a class="st" href="#{sid}"><b>{t}</b><span>{s}</span></a>' for sid, t, s in [
            ("collect", "Collect", "connectors/"), ("verify", "Verify", "verify_signature()"), ("map", "Map", "normalize()"),
            ("pii", "Redact", "pii.redact()"), ("merge", "Merge", "correlate()"), ("deliver", "Deliver", "Outbox.deliver()")])
    page = TEMPLATE.replace("{FLOW}", flow).replace("{NAV}", nav).replace("{SECTIONS}", secs).replace("{QA}", qa)
    with open(os.path.join(ROOT, "how-it-works.html"), "w", encoding="utf-8") as f:
        f.write(page)
    print("wrote how-it-works.html")


TEMPLATE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>How Switchboard Works</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Archivo:wdth,wght@100..125,400..800&family=IBM+Plex+Mono:wght@400;500&display=swap" rel="stylesheet">
<style>
/* VOICE: a patient engineer explaining their system, one step at a time
   IDEA: an annotated wiring diagram: the real code, with notes in the margin
   PICTURE: the six-step flow strip, then each step's real code with highlighted lines
   COLOUR and TYPE: Switchboard's white panel, ink, cable blue as accent; Archivo + IBM Plex Mono
   LAYOUT: one reading column, sticky section links, full-width code */
:root{color-scheme:light dark;--bg:light-dark(#ffffff,#0f1213);--sub:light-dark(#f3f4f2,#171b1d);--ink:light-dark(#15181a,#e8ebea);--mute:light-dark(#5d6468,#98a2a6);
  --line:light-dark(#dfe2df,#283034);--acc:light-dark(#2563a8,#6aa8ec);--accbg:light-dark(#e8f0f9,#14243a);--codebg:#14181b;--codeink:#e6eaec;--hl:rgba(106,168,236,.16);
  --amb:light-dark(#8a5a00,#eec06a);--ambbg:light-dark(#fbf0d9,#2c2410)}
:root[data-theme=light]{color-scheme:light}:root[data-theme=dark]{color-scheme:dark}
*{box-sizing:border-box;min-width:0}
body{margin:0;background:var(--bg);color:var(--ink);font:17px/1.65 Archivo,system-ui,sans-serif;overflow-x:clip}
.band{padding:clamp(28px,4vw,56px) max(5vw,16px)}.wrap{max-width:900px;margin:0 auto}
header.band{background:var(--ink);color:var(--bg)}
h1{font-weight:800;font-stretch:112%;font-size:clamp(32px,4.6vw,50px);line-height:1.05;margin:0 0 12px;text-wrap:balance}
h2{font-weight:800;font-stretch:106%;font-size:clamp(26px,3.2vw,34px);line-height:1.12;margin:0 0 6px}
.kick{margin:0 0 4px;font-size:14px;font-weight:600;color:var(--acc)}
header .kick{color:#9cc4f2}
.intro{max-width:65ch;margin:0 0 22px;opacity:.85}
.lede{color:var(--mute);margin:0 0 18px;max-width:65ch}
.flow{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
.flow .st{display:grid;text-decoration:none;color:var(--bg);border:1px solid rgba(255,255,255,.35);border-radius:12px;padding:9px 14px;min-height:44px}
.flow .st:hover{background:rgba(255,255,255,.08)}.flow .st b{font-size:16px}.flow .st span{font:12.5px 'IBM Plex Mono',monospace;opacity:.75}
.flow .ar{opacity:.6;font-size:20px}
nav.scroll{display:flex;gap:6px;overflow-x:auto;padding:10px max(5vw,16px);border-bottom:1px solid var(--line);background:var(--bg)}
nav.scroll a{flex:none;font-size:14px;color:var(--ink);text-decoration:none;border:1px solid var(--line);border-radius:99px;padding:8px 13px}
nav.scroll a:hover{border-color:var(--acc);color:var(--acc)}
@media(min-width:900px){nav.scroll{position:sticky;top:0;z-index:5}}
html{scroll-padding-top:72px}
.sec+.sec{border-top:1px solid var(--line)}
.cap{font:12.5px 'IBM Plex Mono',monospace;color:var(--mute);margin:0 0 6px}
pre.code{background:var(--codebg);color:var(--codeink);border-radius:12px;padding:14px 0;margin:0;overflow-x:auto;font:13.5px/1.65 'IBM Plex Mono',ui-monospace,monospace}
pre.code span{display:block;padding:0 16px 0 0;white-space:pre}
pre.code i{display:inline-block;width:3.4em;text-align:right;padding-right:1em;color:#6b7a82;font-style:normal;user-select:none}
pre.code span.hl{background:var(--hl);box-shadow:inset 4px 0 0 #6aa8ec}pre.code span.hl i{color:#9cc4f2}
.notes{margin:14px 0 0;padding-left:20px}.notes li{margin:6px 0}
code{font:0.86em 'IBM Plex Mono',monospace;background:var(--sub);border:1px solid var(--line);border-radius:5px;padding:0 4px;overflow-wrap:anywhere}
.ex{margin-top:16px;background:var(--accbg);border-radius:12px;padding:16px 18px}
.exh{margin:0 0 8px;font-weight:700}.arrow{margin:10px 0 0;font-size:15px}
table{width:100%;border-collapse:collapse;font-size:15px;background:var(--bg);border-radius:8px;overflow:hidden}
th,td{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line);vertical-align:top}th{font-size:13px;color:var(--mute);font-weight:500}
.tip{margin:14px 0 0;background:var(--ambbg);border-left:4px solid var(--amb);padding:10px 12px;border-radius:0 8px 8px 0;font-size:15px}
.score{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:8px 0 14px}
@media(max-width:700px){.score{grid-template-columns:repeat(2,minmax(0,1fr))}}
.score div{background:var(--sub);border-radius:12px;padding:14px 16px}
.score b{display:block;font-weight:800;font-stretch:112%;font-size:32px;line-height:1;color:var(--acc)}.score span{font-size:14px;color:var(--mute)}
#faq{background:var(--sub)}
details{background:var(--bg);border:1px solid var(--line);border-radius:12px;margin:10px 0}
summary{cursor:pointer;padding:14px 16px;font-weight:600;list-style:none;display:flex;gap:10px;align-items:baseline;min-height:44px}
summary::-webkit-details-marker{display:none}
.qn{font:500 13px 'IBM Plex Mono',monospace;color:var(--acc);flex:none}
details p{margin:0;padding:0 16px 16px 52px}
.pitch{margin-top:22px;background:var(--ink);color:var(--bg);border-radius:14px;padding:20px 22px}.pitch p{margin:0}.pitch .h{font-weight:800;font-size:20px;margin-bottom:6px}
.back{display:flex;justify-content:space-between;flex-wrap:wrap;gap:8px;padding:10px max(5vw,16px);background:var(--sub);font-size:14px;border-bottom:1px solid var(--line)}
.back a{color:var(--acc);text-decoration:none;font-weight:600}
footer{font-size:13px;color:var(--mute)}
:focus-visible{outline:2px solid var(--acc);outline-offset:2px}
@media(max-width:600px){table{font-size:13px}details p{padding-left:16px}pre.code{font-size:12.5px}}
</style></head><body>
<div class="back"><a href="./">← Back to the Switchboard demo</a><span>Built by Kevin Delacruz · <a href="https://github.com/centerdata27/switchboard-hotel-integrations">Source on GitHub</a></span></div>
<header class="band"><div class="wrap">
<p class="kick">Switchboard · how it works</p>
<h1>How Switchboard turns four messy systems into clean tickets, line by line</h1>
<p class="intro">Every record from the PMS, the work-order export, the IT inbox and the in-room devices goes through the same six steps. Each section shows the real Python with the important lines highlighted, then explains it in plain English.</p>
<div class="flow">{FLOW}</div>
</div></header>
<nav class="scroll" aria-label="Sections">{NAV}<a href="#measure">7. Measure it</a><a href="#faq">Common questions</a></nav>
{SECTIONS}
<section class="band sec" id="measure"><div class="wrap"><p class="kick">Step 7</p><h2>Measure it</h2>
<p class="lede">One sample night at a made-up hotel, run through the real pipeline (<code>python -m switchboard</code>).</p>
<div class="score"><div><b>17 → 8</b><span>raw records to tickets</span></div><div><b>3</b><span>problems reported by 3 systems each, merged</span></div><div><b>0</b><span>guest details in anything sent</span></div><div><b>20</b><span>automated tests passing</span></div></div>
<p class="tip">These are sample records I wrote to cover the hard cases, not real hotel data. The real test is a shadow run next to a hotel's current process.</p>
</div></section>
<section class="band" id="faq"><div class="wrap"><p class="kick">FAQ</p><h2>Common questions</h2>{QA}
<div class="pitch"><p class="h">Switchboard in 30 seconds</p><p>Hotels already have a PMS, a work-order tool, an IT inbox and smart devices, and none of them talk to each other. Switchboard connects to all of them read-only, maps their messy formats to one schema from a config file, blocks forged device alerts, removes guest personal data, merges reports of the same problem into one incident, and sends it to Playbook or InTell. Nothing gets replaced and nothing gets dropped.</p></div>
</div></section>
<footer class="band"><div class="wrap">Switchboard is a portfolio project, part of the Playbook, InTell and Switchboard set. All records are sample data from a made-up hotel.</div></footer>
</body></html>"""

if __name__ == "__main__":
    build()
