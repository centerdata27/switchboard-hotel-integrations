"""Builds index.html: runs the real pipeline twice (normal night, PMS outage) and embeds both traces."""
import json, os, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
traces = {}
for name, extra in (("normal", []), ("down", ["--pms-down"])):
    out = os.path.join(tempfile.gettempdir(), f"sb_{name}.json")
    subprocess.run([sys.executable, "-m", "switchboard", "--trace", out, *extra], cwd=ROOT, check=True, capture_output=True)
    traces[name] = json.dumps(json.load(open(out)), separators=(",", ":")).replace("</", "<\\/")
html = open(os.path.join(ROOT, "demo", "index.template.html"), encoding="utf-8").read()
html = html.replace("__TRACE_NORMAL__", traces["normal"]).replace("__TRACE_DOWN__", traces["down"])
open(os.path.join(ROOT, "index.html"), "w", encoding="utf-8").write(html)
print("wrote index.html")
